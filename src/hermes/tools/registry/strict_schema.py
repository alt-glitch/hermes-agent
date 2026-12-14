"""Tool parameter schemas in the shape strict OpenAI-compatible backends accept.

Strict proxies read a missing `required` as `null` and reject `type` arrays, bare-string schemas
and combinators at the top level, so: every object node gets `properties` and a `required` list
naming only its own properties, a `type` array becomes one type (or an `anyOf`) plus `nullable`,
a union of one real branch and `null` becomes that branch marked `nullable`, and the top level is
an object without `allOf`/`anyOf`/`oneOf`/`enum`/`not`. Built-in schemas only: their property
keys already match the provider pattern and they hold no `$ref`.
"""

import copy
from collections.abc import Mapping
from enum import Enum, auto
from typing import Any


class _Slot(Enum):
    """What a keyword's value holds, which decides how it is rewritten."""

    SCHEMA = auto()            # a schema, or a list of schemas
    SCHEMA_OR_BOOL = auto()    # `items` / `additionalProperties`: `false` is meaningful
    NAMED = auto()             # name -> schema
    DEPENDENCIES = auto()      # name -> schema, or name -> list of names


_SLOTS: dict[str, _Slot] = {
    **dict.fromkeys(("properties", "$defs", "definitions", "patternProperties", "dependentSchemas"), _Slot.NAMED),
    **dict.fromkeys(("items", "additionalProperties"), _Slot.SCHEMA_OR_BOOL),
    **dict.fromkeys(("additionalItems", "unevaluatedItems", "unevaluatedProperties", "contains", "propertyNames",
                     "not", "if", "then", "else", "anyOf", "oneOf", "allOf", "prefixItems"), _Slot.SCHEMA),
    "dependencies": _Slot.DEPENDENCIES,
}
_TYPE_NAMES = frozenset({"string", "number", "integer", "boolean", "array", "null"})
# Annotations a collapsed union keeps from its wrapper.
_ANNOTATIONS = ("title", "description", "default", "examples")
_NOT_AT_TOP = frozenset({"allOf", "anyOf", "oneOf", "enum", "not"})


def tool(definition: dict[str, Any]) -> dict[str, Any]:
    """A deep copy of one `{"type": "function", "function": ...}` entry with strict parameters."""
    out = copy.deepcopy(definition)
    function = out.get("function")
    if isinstance(function, dict):
        function["parameters"] = parameters(function.get("parameters"))
    return out


def parameters(params: Any) -> dict[str, Any]:
    """The provider-safe parameters: `rules` without the root keywords providers refuse."""
    return served(rules(params))


def rules(params: Any) -> dict[str, object]:
    """*params* rewritten as `parameters` does, keeping a root `allOf`/`anyOf`/`oneOf`/`enum`/`not`: the
    rules arguments are validated against, which a provider cannot be sent."""
    if not isinstance(params, dict):
        return _empty_object()
    root = _rewrite_object(params)
    root["type"] = "object"
    if not isinstance(root.get("properties"), dict):
        root["properties"] = {}
    if not isinstance(root.get("required"), list):
        root["required"] = []
    return _collapse_nullable(root)


def served(rules: Mapping[str, object]) -> dict[str, object]:
    """*rules* (from `rules`) as a provider may be sent them."""
    return {key: value for key, value in rules.items() if key not in _NOT_AT_TOP}


def drops(rules: Mapping[str, object]) -> bool:
    """Whether serving *rules* loses one of them (a root combinator)."""
    return any(key in rules for key in _NOT_AT_TOP)


def _empty_object() -> dict[str, Any]:
    return {"type": "object", "properties": {}, "required": []}


def _schema(node: Any) -> Any:
    """Any value in a schema position, rewritten; nested unions are collapsed bottom-up."""
    if isinstance(node, str):
        return {"type": node} if node in _TYPE_NAMES else _empty_object()
    if isinstance(node, list):
        return [_schema(item) for item in node]
    if isinstance(node, dict):
        return _collapse_nullable(_rewrite_object(node))
    return node


def _rewrite_object(node: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, value in node.items():
        if key == "type" and isinstance(value, list):
            _spread_type_list(value, out)
        elif key == "required" and isinstance(value, bool):
            continue  # a draft-3 per-property flag; the parent lists the name below
        else:
            out[key] = _keyword(key, value)
    props = node.get("properties")
    flagged = ([name for name, prop in props.items() if isinstance(prop, dict) and prop.get("required") is True]
               if isinstance(props, dict) else [])
    if flagged:
        listed = out["required"] if isinstance(out.get("required"), list) else []
        out["required"] = listed + [name for name in flagged if name not in listed]
    if out.get("type") == "object":
        if not isinstance(out.get("properties"), dict):
            out["properties"] = {}
        listed = out.get("required")
        out["required"] = ([name for name in listed if isinstance(name, str) and name in out["properties"]]
                           if isinstance(listed, list) else [])
    return out


def _keyword(key: str, value: Any) -> Any:
    match _SLOTS.get(key):
        case _Slot.NAMED if isinstance(value, dict):
            return {name: _schema(sub) for name, sub in value.items()}
        case _Slot.DEPENDENCIES if isinstance(value, dict):
            return {name: _schema(sub) if isinstance(sub, dict) else copy.deepcopy(sub) for name, sub in value.items()}
        case _Slot.SCHEMA_OR_BOOL:
            return value if isinstance(value, bool) else _schema(value)
        case _Slot.SCHEMA:
            return _schema(value)
        case _:
            return copy.deepcopy(value)  # defaults, consts, enums and extension metadata are data


def _spread_type_list(types: list[Any], out: dict[str, Any]) -> None:
    """`["string", "null"]` -> `"string"` + nullable; several real types -> `anyOf`."""
    real = [name for name in types if isinstance(name, str) and name != "null"]
    if not real:
        out["type"] = "null" if "null" in types else "object"
        return
    if len(real) == 1:
        out["type"] = real[0]
    else:
        out["anyOf"] = [{"type": name} for name in real]
    if "null" in types:
        out.setdefault("nullable", True)


def _collapse_nullable(node: dict[str, Any]) -> dict[str, Any]:
    """`anyOf`/`oneOf` of one real branch and `null` becomes that branch with `nullable: true`
    (which keeps "null" -> None coercion); optionality already lives in the parent's `required`.
    Its children are already collapsed."""
    for union in ("anyOf", "oneOf"):
        branches = node.get(union)
        if not isinstance(branches, list):
            continue
        real = [b for b in branches if not (isinstance(b, dict) and b.get("type") == "null")]
        if len(real) != 1 or len(real) == len(branches):
            continue
        merged = dict(real[0]) if isinstance(real[0], dict) else {}
        merged.setdefault("nullable", True)
        for key in _ANNOTATIONS:
            if key in node and key not in merged and not (key == "default" and "$ref" in merged):
                merged[key] = node[key]
        return merged
    return node
