"""MCP tools as the model sees them: names, parameter schemas, and the way back to the server's keys.

- `tool_name(server, tool)`: `mcp__<server>__<tool>`, every character outside `[A-Za-z0-9_]`
  replaced by `_`, cut to 64 characters with `_` and 8 hex of its sha256 when longer.
- `convert(server, tool)`: the function schema plus `Keys`, the renames the model-facing schema
  made. Providers reject property keys outside `[a-zA-Z0-9_.-]{1,64}`, so such keys are renamed;
  `Keys` is built in the same walk that renames (TS07: no second walker can drift from the first)
  and `Keys.restore(arguments)` maps a call's arguments back to the server's spelling. A union's
  branches describe one position of the arguments, so their keys share one table and one name
  never means two different keys.
- `utility_schemas(server)`: list_resources, read_resource, list_prompts, get_prompt.
"""

import hashlib
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any

from hermes.core.text import strip_tool_metadata_text
from hermes.tools.registry import strict_schema

PREFIX = "mcp__"
NAME_MAX = 64
_BAD_NAME = re.compile(r"[^A-Za-z0-9_]")
_KEY_OK = re.compile(r"^[a-zA-Z0-9_.-]{1,64}$")
_KEY_BAD = re.compile(r"[^a-zA-Z0-9_.-]")
_UNIONS = ("anyOf", "oneOf")
_UNION_META = ("title", "description", "default", "examples")
_NAMED = ("properties", "patternProperties", "$defs", "definitions", "dependentSchemas")
# Keywords whose schemas describe the same instance as their parent.
_SAME = ("anyOf", "oneOf", "allOf", "not", "if", "then", "else")
_ITEMS = ("items", "prefixItems", "additionalItems", "contains", "unevaluatedItems")
_REST = ("additionalProperties", "unevaluatedProperties")
# Values the server matches on exactly, and literal data: never rewritten as text.
_EXACT = frozenset({"enum", "const", "required", "$ref", "pattern", "dependentRequired", "discriminator"})
_CONST_TYPES: dict[type, str] = {bool: "boolean", int: "integer", float: "number", str: "string"}


def component(value: Any) -> str:
    return _BAD_NAME.sub("_", str(value or ""))


def tool_name(server: str, tool: str) -> str:
    full = f"{PREFIX}{component(server)}__{component(tool)}"
    if len(full) <= NAME_MAX:
        return full
    suffix = "_" + hashlib.sha256(full.encode()).hexdigest()[:8]
    return full[:NAME_MAX - len(suffix)] + suffix


# --- the way back to the server's keys -----------------------------------------------------------


@dataclass(frozen=True, slots=True)
class _Place:
    """One position in the arguments: renamed keys there, and where each key's value lives."""

    names: Mapping[str, str]              # model spelling -> server spelling
    fields: Mapping[str, int]             # model spelling -> position of its value
    items: tuple[int, ...]
    rest: tuple[int, ...]                 # values of keys no `properties` lists
    also: tuple[int, ...]                 # positions a `$ref` here points at


@dataclass(frozen=True, slots=True)
class Keys:
    """The renames of one tool's parameters, as a table of argument positions (position 0 is the
    arguments object itself). Holds no knowledge of JSON Schema: the converting walk built it."""

    places: tuple[_Place, ...]

    def restore(self, args: Mapping[str, Any]) -> dict[str, Any]:
        return self._value(dict(args), frozenset({0}))

    def _closure(self, at: frozenset[int]) -> list[_Place]:
        seen, todo = set(), list(at)
        while todo:
            i = todo.pop()
            if i not in seen and 0 <= i < len(self.places):
                seen.add(i)
                todo.extend(self.places[i].also)
        return [self.places[i] for i in sorted(seen)]

    def _value(self, value: Any, at: frozenset[int]) -> Any:
        places = self._closure(at)
        if not places:
            return value
        if isinstance(value, list):
            inner = frozenset(i for p in places for i in p.items)
            return [self._value(v, inner) for v in value] if inner else value
        if not isinstance(value, dict):
            return value
        out: dict[str, Any] = {}
        for key, item in value.items():
            original = next((p.names[key] for p in places if key in p.names), key)
            listed = [p.fields[key] for p in places if key in p.fields]
            inner = frozenset(listed) if listed else frozenset(i for p in places for i in p.rest)
            out[original] = self._value(item, inner) if inner else item
        return out


@dataclass
class _Builder:
    """The positions while the walk runs; frozen into `Keys` when it ends."""

    names: list[dict[str, str]] = field(default_factory=list)       # model -> server
    forward: list[dict[str, str]] = field(default_factory=list)     # server -> model
    taken: list[set[str]] = field(default_factory=list)
    fields: list[dict[str, int]] = field(default_factory=list)       # server spelling -> position
    items: list[int | None] = field(default_factory=list)
    rest: list[int | None] = field(default_factory=list)
    also: list[list[int]] = field(default_factory=list)
    defs: dict[str, int] = field(default_factory=dict)
    renamed: bool = False
    claiming: bool = True      # the first pass only reserves the conforming keys of every position

    def new(self) -> int:
        for column in (self.names, self.forward, self.fields):
            column.append({})
        self.taken.append(set())
        self.items.append(None)
        self.rest.append(None)
        self.also.append([])
        return len(self.taken) - 1

    def child(self, column: list[int | None], at: int) -> int:
        if column[at] is None:
            column[at] = self.new()
        result = column[at]
        assert result is not None
        return result

    def field_of(self, at: int, name: str) -> int:
        if name not in self.fields[at]:
            self.fields[at][name] = self.new()
        return self.fields[at][name]

    def spell(self, at: int, key: str) -> str:
        """The model's spelling of *key* at position *at*, the same for every branch there. While
        claiming, conforming keys are reserved so no rename can take one later."""
        if _KEY_OK.match(key):
            self.taken[at].add(key)
            return key
        if self.claiming:
            return key
        if key in self.forward[at]:
            return self.forward[at][key]
        base = _KEY_BAD.sub("_", key)[:64] or "param"
        candidate, n = base, 2
        while candidate in self.taken[at]:
            candidate, n = base[:64 - len(f"_{n}")] + f"_{n}", n + 1
        self.taken[at].add(candidate)
        self.forward[at][key], self.names[at][candidate] = candidate, key
        self.renamed = True
        return candidate

    def freeze(self) -> Keys | None:
        if not self.renamed:
            return None
        def ids(value: int | None) -> tuple[int, ...]:
            return () if value is None else (value,)
        return Keys(tuple(_Place(self.names[i], {self.forward[i].get(k, k): v for k, v in self.fields[i].items()},
                                 ids(self.items[i]), ids(self.rest[i]), tuple(sorted(set(self.also[i]))))
                          for i in range(len(self.taken))))


# --- the normalising passes (each bottom-up over the whole tree, in this order) ------------------


def _bottom_up(node: Any, fn: Callable[[dict[str, Any]], Any]) -> Any:
    if isinstance(node, list):
        return [_bottom_up(item, fn) for item in node]
    if not isinstance(node, dict):
        return node
    return fn({k: _bottom_up(v, fn) for k, v in node.items()})


def _local_refs(node: Any) -> Any:
    """`definitions` becomes `$defs` where it is a keyword (never a property named so)."""
    if isinstance(node, list):
        return [_local_refs(item) for item in node]
    if not isinstance(node, dict):
        return node
    out = {}
    for key, value in node.items():
        if key in ("properties", "patternProperties") and isinstance(value, dict):
            out[key] = {name: _local_refs(sub) for name, sub in value.items()}
        else:
            out["$defs" if key == "definitions" else key] = _local_refs(value)
    ref = out.get("$ref")
    if isinstance(ref, str) and ref.startswith("#/definitions/"):
        out["$ref"] = "#/$defs/" + ref[len("#/definitions/"):]
    return out


def _is_null(branch: Any) -> bool:
    return isinstance(branch, dict) and branch.get("type") == "null"


def _carry(outer: dict[str, Any], into: dict[str, Any], *, ref_default: bool) -> dict[str, Any]:
    for key in _UNION_META:
        if key in outer and key not in into and not (ref_default and key == "default" and "$ref" in into):
            into[key] = outer[key]
    return into


def _nullable(node: dict[str, Any]) -> Any:
    """A union of one real branch and `null` is that branch, `nullable: true`."""
    for key in _UNIONS:
        branches = node.get(key)
        if isinstance(branches, list):
            real = [b for b in branches if not _is_null(b)]
            if len(real) == 1 and len(real) != len(branches):
                survivor = dict(real[0]) if isinstance(real[0], dict) else {}
                survivor.setdefault("nullable", True)
                return _bottom_up(_carry(node, survivor, ref_default=True), _nullable)
    return node


def _const_type(branch: Any) -> str | None:
    if not isinstance(branch, dict) or "const" not in branch or set(branch) - {"const", "type", "title", "description"}:
        return None
    kind = _CONST_TYPES.get(type(branch["const"]))
    return kind if branch.get("type") in (None, kind) else None


def _consts(node: dict[str, Any]) -> Any:
    """A union of same-typed `const` branches is an `enum`."""
    for key in _UNIONS:
        branches = node.get(key)
        if not isinstance(branches, list) or not branches:
            continue
        nulls = [b for b in branches if _is_null(b) and "const" not in b]
        consts = [b for b in branches if b not in nulls]
        kinds = {_const_type(b) for b in consts}
        if len(nulls) > 1 or not consts or len(kinds) != 1 or None in kinds:
            continue
        out: dict[str, Any] = {"type": kinds.pop(), "enum": [b["const"] for b in consts]}
        if nulls:
            out["nullable"] = True
        return _carry(node, out, ref_default=False)
    return node


def _repair(node: Any, root: bool = False) -> Any:
    """An object-shaped node gets `type: object`, a `properties` map and a `required` list naming only
    its own properties. A bare `required` fragment inside a union is a constraint, left alone."""
    if isinstance(node, list):
        return [_repair(item) for item in node]
    if not isinstance(node, dict):
        return node
    out = {key: ({n: _repair(s) for n, s in value.items()} if key in _NAMED and isinstance(value, dict)
                 else _repair(value)) for key, value in node.items()}
    if root or "properties" in out or "type" in node:
        if not out.get("type") and ("properties" in out or "required" in out):
            out["type"] = "object"
        if out.get("type") == "object":
            props = out["properties"] = out["properties"] if isinstance(out.get("properties"), dict) else {}
            required = out.get("required")
            out["required"] = ([r for r in required if isinstance(r, str) and r in props]
                               if isinstance(required, list) else [])
    return out


# --- the walk that renames keys and records the way back -----------------------------------------


def _text(value: Any) -> Any:
    """Free text (descriptions, titles, defaults, examples) without invisible tag or bidi characters."""
    if isinstance(value, str):
        return strip_tool_metadata_text(value)
    if isinstance(value, list):
        return [_text(v) for v in value]
    if isinstance(value, dict):
        return {k: _text(v) for k, v in value.items()}
    return value


def _walk(node: Any, at: int, b: _Builder) -> Any:
    if isinstance(node, list):
        return [_walk(item, at, b) for item in node]
    if not isinstance(node, dict):
        return node
    props = node.get("properties")
    spelled = {k: b.spell(at, k) for k in props} if isinstance(props, dict) else {}
    out: dict[str, Any] = {}
    for key, value in node.items():
        out[key] = _child(key, value, at, b, spelled)
    ref = node.get("$ref")
    if isinstance(ref, str) and ref.startswith("#/$defs/"):
        b.also[at].append(b.defs.setdefault(ref, b.new()))
    return out


def _child(key: str, value: Any, at: int, b: _Builder, spelled: Mapping[str, str]) -> Any:
    if key == "properties" and isinstance(value, dict):
        return {spelled[k]: _walk(v, b.field_of(at, k), b) for k, v in value.items()}
    if key == "required" and isinstance(value, list):
        return [b.forward[at].get(r, r) if isinstance(r, str) else r for r in value]
    if key == "$defs" and isinstance(value, dict):
        return {name: _walk(sub, b.defs.setdefault(f"#/$defs/{name}", b.new()), b) for name, sub in value.items()}
    if key in ("patternProperties",) and isinstance(value, dict):
        return {name: _walk(sub, b.child(b.rest, at), b) for name, sub in value.items()}
    if key == "dependentSchemas" and isinstance(value, dict):
        return {name: _walk(sub, at, b) for name, sub in value.items()}
    if key in _SAME:
        return _walk(value, at, b)
    if key in _ITEMS:
        return _walk(value, b.child(b.items, at), b)
    if key in _REST:
        return value if isinstance(value, bool) else _walk(value, b.child(b.rest, at), b)
    return value if key in _EXACT else _text(value)


def _drop_ref_defaults(node: Any) -> Any:
    def strip(out: dict[str, Any]) -> dict[str, Any]:
        if "$ref" in out:
            out.pop("default", None)
        return out
    return _bottom_up(node, strip)


def parameters(raw: Any) -> tuple[dict[str, Any], Keys | None]:
    """The model-facing parameters of an MCP `inputSchema`, and the renames they hold."""
    rules, keys = _rules(raw)
    return strict_schema.served(rules), keys


def _rules(raw: Any) -> tuple[dict[str, object], Keys | None]:
    """`parameters` with the root rules a provider cannot be sent still in (`strict_schema.rules`)."""
    if not isinstance(raw, dict) or not raw:
        return strict_schema.rules({"type": "object", "properties": {}}), None
    normalized = _repair(_bottom_up(_bottom_up(_local_refs(raw), _nullable), _consts), root=True)
    if not isinstance(normalized, dict):
        return strict_schema.rules({"type": "object", "properties": {}}), None
    builder = _Builder()
    root = builder.new()
    _walk(normalized, root, builder)            # the same walk twice: reserve, then rename
    builder.claiming = False
    walked = _walk(normalized, root, builder)
    return _drop_ref_defaults(strict_schema.rules(walked)), builder.freeze()


@dataclass(frozen=True, slots=True)
class Converted:
    """One MCP tool for the surface: `schema` is `{name, description, parameters}`."""

    tool: str                       # the server's own name for it
    schema: Mapping[str, Any]
    keys: Keys | None = None
    read_only: bool = False
    rules: Mapping[str, object] | None = None   # the parameters with the root rules `schema` had to drop; None: none


def convert(server: str, tool: Mapping[str, Any]) -> Converted:
    name = str(tool.get("name") or "")
    rules, keys = _rules(tool.get("inputSchema"))
    description = tool.get("description") or f"MCP tool {name} from {server}"
    annotations = tool.get("annotations")
    read_only = isinstance(annotations, Mapping) and annotations.get("readOnlyHint") is True
    return Converted(name, {"name": tool_name(server, name), "description": strip_tool_metadata_text(str(description)),
                            "parameters": strict_schema.served(rules)}, keys, read_only,
                     rules if strict_schema.drops(rules) else None)


_UTILITIES: tuple[tuple[str, str, str, dict[str, Any], list[str] | None], ...] = (
    ("list_resources", "resources", "List available resources from MCP server '{server}'", {}, None),
    ("read_resource", "resources", "Read a resource by URI from MCP server '{server}'",
     {"uri": {"type": "string", "description": "URI of the resource to read"}}, ["uri"]),
    ("list_prompts", "prompts", "List available prompts from MCP server '{server}'", {}, None),
    ("get_prompt", "prompts", "Get a prompt by name from MCP server '{server}'",
     {"name": {"type": "string", "description": "Name of the prompt to retrieve"},
      "arguments": {"type": "object", "description": "Optional arguments to pass to the prompt", "properties": {},
                    "additionalProperties": True}}, ["name"]),
)


def utility_schemas(server: str, capabilities: Mapping[str, Any], *, resources: bool,
                    prompts: bool) -> list[Converted]:
    """The utility tools for the capabilities the server advertises and the config allows."""
    allowed = {"resources": resources and "resources" in capabilities,
               "prompts": prompts and "prompts" in capabilities}
    out = []
    for op, capability, description, properties, required in _UTILITIES:
        if not allowed[capability]:
            continue
        params: dict[str, Any] = {"type": "object", "properties": {k: dict(v) for k, v in properties.items()}}
        if required is not None:
            params["required"] = list(required)
        schema = {"name": tool_name(server, op), "description": description.format(server=server),
                  "parameters": strict_schema.parameters(params)}
        out.append(Converted(op, schema, None, read_only=True))
    return out
