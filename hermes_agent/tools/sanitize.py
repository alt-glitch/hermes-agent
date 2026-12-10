"""Parameter schemas as strict OpenAI-compatible backends accept them.

Every object node carries `properties` and a `required` list (a missing `required` reads as `null` on
strict proxies), `type` arrays become a single type plus `nullable` or an `anyOf`, bare-string
schemas become objects, nullable unions collapse to their one real branch, and the top level loses
combinators Codex rejects there. Built-in schemas only: property keys already match the provider
pattern and hold no `$ref`, so the old key-renaming and `$ref` passes have nothing to do here.
"""
from __future__ import annotations

import copy
from collections.abc import Callable
from typing import Any

_BARE_TYPES = frozenset({"object", "string", "number", "integer", "boolean", "array", "null"})
_SCHEMA_MAPS = frozenset({"properties", "$defs", "definitions", "patternProperties", "dependentSchemas"})
_SCHEMA_CHILDREN = frozenset({
    "items", "additionalItems", "additionalProperties", "unevaluatedItems", "unevaluatedProperties", "contains",
    "propertyNames", "not", "if", "then", "else", "anyOf", "oneOf", "allOf", "prefixItems"})
_UNION_KEYS = ("anyOf", "oneOf")
_UNION_META = ("title", "description", "default", "examples")
_TOP_LEVEL_FORBIDDEN = ("allOf", "anyOf", "oneOf", "enum", "not")


def _empty_object() -> dict[str, Any]:
    return {"type": "object", "properties": {}, "required": []}


def _type_array(value: list[Any], out: dict[str, Any]) -> None:
    non_null = [t for t in value if isinstance(t, str) and t != "null"]
    if not non_null:
        out["type"] = "null" if "null" in value else "object"
        return
    if len(non_null) == 1:
        out["type"] = non_null[0]
    else:
        out["anyOf"] = [{"type": t} for t in non_null]
    if "null" in value:
        out.setdefault("nullable", True)


def _child(key: str, value: Any) -> Any:
    if key == "type" and isinstance(value, list):
        return None  # handled by the caller, it may write two keys
    if key in _SCHEMA_MAPS and isinstance(value, dict):
        return {k: _node(v) for k, v in value.items()}
    if key == "dependencies" and isinstance(value, dict):
        return {k: _node(v) if isinstance(v, dict) else copy.deepcopy(v) for k, v in value.items()}
    if key in ("items", "additionalProperties"):
        return value if isinstance(value, bool) else _node(value)
    if key in _SCHEMA_CHILDREN:
        return _node(value)
    return copy.deepcopy(value)  # defaults, consts, literal lists and extension metadata are data


def _node(node: Any) -> Any:
    if isinstance(node, str):
        return {"type": node} if node in _BARE_TYPES and node != "object" else _empty_object()
    if isinstance(node, list):
        return [_node(item) for item in node]
    if not isinstance(node, dict):
        return node
    out: dict[str, Any] = {}
    for key, value in node.items():
        if key == "type" and isinstance(value, list):
            _type_array(value, out)
        elif key == "required" and isinstance(value, bool):
            continue  # a legacy per-property flag, lifted by the parent below
        else:
            out[key] = _child(key, value)
    props = node.get("properties")
    if isinstance(props, dict):
        lifted = [k for k, v in props.items() if isinstance(v, dict) and v.get("required") is True]
        if lifted:
            required = out.get("required") if isinstance(out.get("required"), list) else []
            out["required"] = required + [k for k in lifted if k not in required]
    if out.get("type") == "object":
        if not isinstance(out.get("properties"), dict):
            out["properties"] = {}
        required = out.get("required")
        out["required"] = ([r for r in required if isinstance(r, str) and r in out["properties"]]
                           if isinstance(required, list) else [])
    return out


def _rewrite(schema: Any, fn: Callable[[dict[str, Any]], Any]) -> Any:
    if isinstance(schema, list):
        return [_rewrite(item, fn) for item in schema]
    if not isinstance(schema, dict):
        return schema
    return fn({k: _rewrite(v, fn) for k, v in schema.items()})


def _collapse_nullable(node: dict[str, Any]) -> Any:
    """A union of one real branch and `null` becomes that branch (`nullable: true` keeps "null" -> None
    coercion); optionality already lives in the parent's `required`."""
    for key in _UNION_KEYS:
        variants = node.get(key)
        if not isinstance(variants, list):
            continue
        real = [v for v in variants if not (isinstance(v, dict) and v.get("type") == "null")]
        if len(real) == 1 and len(real) != len(variants):
            out = dict(real[0]) if isinstance(real[0], dict) else {}
            out.setdefault("nullable", True)
            for meta in _UNION_META:
                if meta in node and meta not in out and not (meta == "default" and "$ref" in out):
                    out[meta] = node[meta]
            return _rewrite(out, _collapse_nullable)
    return node


def parameters(params: Any) -> dict[str, Any]:
    if not isinstance(params, dict):
        return _empty_object()
    top = _node(params)
    top = dict(top) if isinstance(top, dict) else {}
    top["type"] = "object"
    if not isinstance(top.get("properties"), dict):
        top["properties"] = {}
    if not isinstance(top.get("required"), list):
        top["required"] = []
    top = _rewrite(top, _collapse_nullable)
    return {k: v for k, v in top.items() if k not in _TOP_LEVEL_FORBIDDEN}


def tool(definition: dict[str, Any]) -> dict[str, Any]:
    """A deep copy of one `{"type": "function", "function": ...}` entry with sanitized parameters."""
    out = copy.deepcopy(definition)
    fn = out.get("function")
    if isinstance(fn, dict):
        fn["parameters"] = parameters(fn.get("parameters"))
    return out
