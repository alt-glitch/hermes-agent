"""Tool-argument coercion: repair values a model emitted in the wrong JSON type.

A value the schema already accepts is returned unchanged. Every spelling of a union
(``type: [A, B]``, ``anyOf``/``oneOf``, ``nullable``, ``allOf``, ``$ref``) is read as one
canonical tuple of single-type branches, so equivalent spellings coerce alike. A rejected
string is parsed under each branch and replaced only when the branches that accept a parse
agree on one value; a number replaces it only when it denotes the string exactly. A bare
value where only an array is accepted is wrapped in a one-element list.
"""

from __future__ import annotations

import json
import logging
import math
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Any, Callable, Mapping

from tools.registry import registry
from tools.schema_sanitizer import resolve_local_schema_ref, unrename_tool_args

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class Branch:
    """One alternative of a canonical union: a JSON type (``None`` accepts every type) and
    the keywords that constrain or describe its values."""

    type: str | None
    schema: Mapping[str, Any]


_ANY = (Branch(None, {}),)
_UNION_KEYWORDS = ("type", "nullable", "anyOf", "oneOf", "allOf", "$ref")

_TYPE_CHECKS: dict[str, Callable[[Any], bool]] = {
    "string": lambda v: isinstance(v, str),
    "integer": lambda v: (isinstance(v, int) and not isinstance(v, bool)) or (isinstance(v, float) and v.is_integer()),
    "number": lambda v: isinstance(v, (int, float)) and not isinstance(v, bool),
    "boolean": lambda v: isinstance(v, bool),
    "null": lambda v: v is None,
    "array": lambda v: isinstance(v, (list, tuple)),
    "object": lambda v: isinstance(v, dict),
}


def branches(schema: Any, root: Any, seen: frozenset[str] = frozenset()) -> tuple[Branch, ...]:
    """The canonical union of *schema*: one Branch per accepted JSON type. ``False`` accepts
    nothing; any other non-dict, an unknown type name and an unresolvable ``$ref`` accept
    anything. A ``$ref`` back to a schema already being expanded for the same value adds
    nothing (the least fixed point: ``Node = anyOf[Node, object]`` is ``object``)."""
    if not isinstance(schema, dict):
        return () if schema is False else _ANY
    ref = schema.get("$ref")
    if isinstance(ref, str):
        if ref in seen:
            return ()
        resolved = resolve_local_schema_ref(schema, root)
        if resolved is schema or not isinstance(resolved, dict):
            return _ANY
        return branches(resolved, root, seen | {ref})
    result = _own_branches(schema)
    for keyword in ("anyOf", "oneOf"):
        alternatives = schema.get(keyword)
        if isinstance(alternatives, list) and alternatives:
            result = _intersect(result, tuple(b for alt in alternatives for b in branches(alt, root, seen)))
    members = schema.get("allOf")
    for member in members if isinstance(members, list) else ():
        result = _intersect(result, branches(member, root, seen))
    return result


def _own_branches(schema: dict) -> tuple[Branch, ...]:
    body = {k: v for k, v in schema.items() if k not in _UNION_KEYWORDS}
    declared = schema.get("type")
    names = [declared] if isinstance(declared, str) else declared if isinstance(declared, list) else []
    if not names or not all(isinstance(name, str) and name in _TYPE_CHECKS for name in names):
        return (Branch(None, body),)
    own = tuple(Branch(name, body) for name in dict.fromkeys(names))
    # OpenAPI ``nullable`` admits null beside the declared type, outside its enum.
    return own + (Branch("null", {}),) if schema.get("nullable") is True and "null" not in names else own


def _meet(a: str | None, b: str | None) -> str | None | bool:
    if a is None or a == b:
        return b
    if b is None:
        return a
    return "integer" if {a, b} == {"integer", "number"} else False


def _merge(a: Mapping[str, Any], b: Mapping[str, Any]) -> Mapping[str, Any]:
    merged = {**a, **b}
    if isinstance(a.get("properties"), dict) and isinstance(b.get("properties"), dict):
        merged["properties"] = {**a["properties"], **b["properties"]}
    return merged


def _intersect(left: tuple[Branch, ...], right: tuple[Branch, ...]) -> tuple[Branch, ...]:
    return tuple(Branch(t, _merge(a.schema, b.schema)) for a in left for b in right
                 if (t := _meet(a.type, b.type)) is not False)


def _json_equal(a: Any, b: Any) -> bool:
    if isinstance(a, bool) or isinstance(b, bool):
        return type(a) is type(b) and a == b
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return a == b
    return type(a) is type(b) and a == b


def _accepts(branch: Branch, value: Any) -> bool:
    if branch.type is not None and not _TYPE_CHECKS[branch.type](value):
        return False
    if "const" in branch.schema and not _json_equal(value, branch.schema["const"]):
        return False
    choices = branch.schema.get("enum")
    return not isinstance(choices, list) or any(_json_equal(value, choice) for choice in choices)


_FAIL = object()


def _parse_number(text: str) -> Any:
    """The int or float *text* spells exactly; ``_FAIL`` for a rounded, underflowed or non-finite value."""
    text = text.strip()
    try:
        return int(text)
    except ValueError:
        pass
    try:
        exact, approx = Decimal(text), float(text)
    except (InvalidOperation, ValueError):
        return _FAIL
    if not exact.is_finite() or not math.isfinite(approx):
        return _FAIL
    if exact == exact.to_integral_value():
        return int(exact)
    return approx if Decimal(repr(approx)) == exact else _FAIL


def _parse_json(text: str, kind: type) -> Any:
    try:
        parsed = json.loads(text)
    except ValueError:
        return _FAIL
    return parsed if isinstance(parsed, kind) else _FAIL


_PARSERS: dict[str, Callable[[str], Any]] = {
    "integer": lambda s: n if isinstance(n := _parse_number(s), int) else _FAIL,
    "number": _parse_number,
    "boolean": lambda s: {"true": True, "false": False}.get(s.strip().lower(), _FAIL),
    "null": lambda s: None if s.strip().lower() == "null" else _FAIL,
    "array": lambda s: _parse_json(s, list),
    "object": lambda s: _parse_json(s, dict),
}


def _repair(value: Any, union: tuple[Branch, ...]) -> Any:
    if isinstance(value, str):
        parsed: list[Any] = []
        for branch in union:
            parse = _PARSERS.get(branch.type)
            candidate = parse(value) if parse else _FAIL
            if candidate is not _FAIL and _accepts(branch, candidate) and not any(
                    type(candidate) is type(p) and candidate == p for p in parsed):
                parsed.append(candidate)
        if parsed:
            return parsed[0] if len(parsed) == 1 else value
    if value is not None and {b.type for b in union} - {"null"} == {"array"}:
        if isinstance(value, str) and value.lstrip().startswith("["):
            logger.warning("coerce_tool_args: %r looks like a JSON array but does not parse; "
                           "passing it as a one-element list", value[:80])
        return [value]
    return value


def _property_schema(schema: Mapping[str, Any], key: str) -> Any:
    """The subschema *schema* applies to member *key*; ``True`` when it leaves the member open."""
    props, extra = schema.get("properties"), schema.get("additionalProperties")
    if isinstance(props, dict) and key in props:
        return props[key]
    if "patternProperties" in schema:
        return True
    return extra if isinstance(extra, (dict, bool)) else True


def _items_schema(schema: Mapping[str, Any]) -> Any:
    items = schema.get("items")
    return items if isinstance(items, (dict, bool)) and "prefixItems" not in schema else True


def _child_coercer(schemas: list[Any], root: Any) -> Callable[[Any], Any] | None:
    """Coerce a member against every subschema an accepting branch applies to it; ``None`` when
    some branch leaves it open (a value that branch accepts must not be touched)."""
    if not schemas or any(s is True for s in schemas):
        return None
    schema = schemas[0] if len(schemas) == 1 else {"anyOf": schemas}
    return lambda child: coerce_value(child, schema, root)


def _coerce_children(value: Any, union: tuple[Branch, ...], root: Any) -> Any:
    accepting = [b.schema for b in union if _accepts(b, value)]
    if isinstance(value, dict):
        out = None
        for key, child in value.items():
            coerce = _child_coercer([_property_schema(s, key) for s in accepting], root)
            new = coerce(child) if coerce else child
            if new is not child:
                out = out if out is not None else dict(value)
                out[key] = new
        return value if out is None else out
    if isinstance(value, list):
        coerce = _child_coercer([_items_schema(s) for s in accepting], root)
        new_items = [coerce(item) for item in value] if coerce else value
        return value if all(n is o for n, o in zip(new_items, value)) else new_items
    return value


def coerce_value(value: Any, schema: Any, root: Any = None) -> Any:
    """*value* repaired against JSON Schema *schema* (local ``$ref``s resolve against *root*,
    default *schema*); the same object when nothing was repaired."""
    root = schema if root is None else root
    union = branches(schema, root)
    if not any(_accepts(branch, value) for branch in union):
        value = _repair(value, union)
    return _coerce_children(value, union, root)


def coerce_tool_args(tool_name: str, args: dict[str, Any]) -> dict[str, Any]:
    """*args* with sanitized keys mapped back to the registered names and values repaired
    against *tool_name*'s registered parameters."""
    if not args or not isinstance(args, dict):
        return args
    parameters = (registry.get_schema(tool_name) or {}).get("parameters")
    if not isinstance(parameters, dict):
        return args
    return coerce_value(unrename_tool_args(parameters, args), parameters)
