"""Tool schemas in the JSON Schema subset Moonshot (Kimi) accepts.

Moonshot answers 400 "not a valid moonshot flavored json schema" when a property has no `type`, when an
`anyOf` parent carries one, when a scalar `enum` holds null or "", when an object lacks a `required`
list (or names a property it does not have), or on `nullable`. These rules repair a copy; on any other
route the schema goes as written.
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

MAPS = frozenset({"properties", "patternProperties", "$defs", "definitions"})
LISTS = frozenset({"anyOf", "oneOf", "allOf", "prefixItems"})
NODES = frozenset({"items", "contains", "not", "additionalProperties", "propertyNames", "if", "then", "else"})
SCALARS = frozenset({"string", "integer", "number", "boolean"})


def is_moonshot(model: str) -> bool:
    name = model.strip().lower()
    tail = name.rsplit("/", 1)[-1]
    return (tail.startswith("kimi-") or tail == "kimi" or tail == "k3" or tail.startswith(("k3.", "k3-"))
            or "moonshot" in name or "/kimi" in name or name.startswith("kimi"))


def _children(node: Mapping[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, value in node.items():
        if key in MAPS and isinstance(value, Mapping):
            out[key] = {name: _repair(child) for name, child in value.items()}
        elif (key in LISTS and isinstance(value, list)) or (key in NODES and isinstance(value, Mapping)):
            out[key] = _repair(value)
        else:
            out[key] = value
    return out


def _typed(node: dict[str, Any]) -> dict[str, Any]:
    kind = node.get("type")
    if isinstance(kind, list):
        return {**node, "type": next((t for t in kind if isinstance(t, str) and t not in ("", "null")), "string")}
    if kind not in (None, ""):
        return node
    if any(key in node for key in ("properties", "required", "additionalProperties")):
        return {**node, "type": "object"}
    if "items" in node or "prefixItems" in node:
        return {**node, "type": "array"}
    enum = node.get("enum")
    if isinstance(enum, list) and enum:
        sample = enum[0]
        kind = "boolean" if isinstance(sample, bool) else "integer" if isinstance(sample, int) else (
            "number" if isinstance(sample, float) else "string")
        return {**node, "type": kind}
    if any(key in node for key in ("if", "then", "else")):
        return node  # a condition on its parent's instance, not a type of its own
    return {**node, "type": "string"}


def _required(node: dict[str, Any]) -> dict[str, Any]:
    names, required = node.get("properties"), node.get("required")
    if not isinstance(required, list):
        return {**node, "required": []}
    if isinstance(names, Mapping):
        return {**node, "required": [r for r in required if r in names]}
    return node


def _repair(node: Any) -> Any:
    if isinstance(node, list):
        return [_repair(item) for item in node]
    if not isinstance(node, Mapping):
        return node
    out = _children(node)
    if isinstance(out.get("anyOf"), list):
        out.pop("type", None)
        branches = [b for b in out["anyOf"] if isinstance(b, Mapping) and b.get("type") != "null"]
        if not branches or len(branches) == len(out["anyOf"]):
            return out
        if len(branches) > 1:
            return {**out, "anyOf": branches}
        out = {**{k: v for k, v in out.items() if k != "anyOf"}, **branches[0]}
        if "anyOf" in out:  # the surviving branch is itself a union: its parent stays untyped
            out.pop("type", None)
            return out
    out.pop("nullable", None)
    if "$ref" not in out:
        out = _typed(out)
    if isinstance(out.get("enum"), list) and out.get("type") in SCALARS:
        kept = [v for v in out["enum"] if v is not None and v != ""]
        out = {**out, "enum": kept} if kept else {k: v for k, v in out.items() if k != "enum"}
    return _required(out) if out.get("type") == "object" else out


def tools(tool_list: Sequence[Mapping[str, Any]]) -> list[Mapping[str, Any]]:
    """Each tool with its parameters repaired; the top level is always an object."""
    out: list[Mapping[str, Any]] = []
    for tool in tool_list:
        function = tool.get("function")
        if not isinstance(function, Mapping):
            out.append(tool)
            continue
        params = function.get("parameters")
        repaired = _repair(params) if isinstance(params, Mapping) else {}
        repaired = {**repaired, "type": "object", "properties": repaired.get("properties", {})}
        out.append({**tool, "function": {**function, "parameters": _required(repaired)}})
    return out
