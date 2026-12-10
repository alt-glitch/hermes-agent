"""Sanitize tool JSON schemas for strict LLM backends. llama.cpp's grammar converter fails on
``{"type": "object"}`` without ``properties``, bare-string schemas and ``type`` arrays; Anthropic
rejects nullable ``anyOf`` at the top of ``input_schema`` and property keys outside its key
pattern; Fireworks rejects ``default`` beside ``$ref``; Codex rejects top-level combinators.
Walks a deep copy and fixes only those shapes. Legacy boolean ``required`` flags are removed
from schema positions, lifting property-level ``true`` flags into the parent's required-name
list; literal defaults/consts are not schemas.

Renamed property keys are recorded by the same walk that renames them (``Renames``), and
``Renames.apply`` maps the model's arguments back to the registered names. Enum values,
``dependentRequired`` and ``discriminator`` are never renamed: the server matches on them.
"""

from __future__ import annotations

import copy
import logging
import re
from dataclasses import dataclass
from typing import Any, Callable, Iterator, Mapping
from urllib.parse import unquote

logger = logging.getLogger(__name__)

# Anthropic (and Bedrock/Vertex/Azure fronting it) reject property keys not matching this; one bad
# key anywhere in the tools array 400s the request.
_PROP_KEY_RE = re.compile(r"^[a-zA-Z0-9_.-]{1,64}$")
_PROP_KEY_BAD_CHARS = re.compile(r"[^a-zA-Z0-9_.-]")
_UNION_KEYS = ("anyOf", "oneOf")
_UNION_META_KEYS = ("title", "description", "default", "examples")  # copied onto replacements


def _empty_object() -> dict:
    return {"type": "object", "properties": {}, "required": []}


def _rewrite(schema: Any, fn: Callable[[dict], Any]) -> Any:
    """Bottom-up map over a schema tree: lists/dicts recurse, then *fn* sees each dict."""
    if isinstance(schema, list):
        return [_rewrite(item, fn) for item in schema]
    if not isinstance(schema, dict):
        return schema
    return fn({k: _rewrite(v, fn) for k, v in schema.items()})


def sanitize_property_key(key: str) -> str:
    """Deterministically map an arbitrary property key to a conforming one."""
    return _PROP_KEY_BAD_CHARS.sub("_", key)[:64] or "param"


def _rename_property_keys(props: dict) -> dict[str, str]:
    """{original_key: conforming_key} for one properties dict (identity entries omitted).
    Deterministic: insertion order, numeric suffixes on collision with a sibling."""
    renames: dict[str, str] = {}
    taken = {k for k in props if _PROP_KEY_RE.fullmatch(k)}
    for key in (k for k in props if not _PROP_KEY_RE.fullmatch(k)):
        base = sanitize_property_key(key)
        candidate, i = base, 2
        while candidate in taken:
            candidate, i = base[: 64 - len(f"_{i}")] + f"_{i}", i + 1
        taken.add(candidate)
        renames[key] = candidate
    return renames


# RFC 6901: an array index is "0" or a number without leading zeros; "~" escapes only "~0" and "~1".
_POINTER_INDEX = re.compile(r"0|[1-9][0-9]*")
_BAD_POINTER_ESCAPE = re.compile(r"~(?![01])")


def _escape(token: str) -> str:
    return token.replace("~", "~0").replace("/", "~1")


def _resolve_pointer(root: Any, pointer: str) -> Any:
    """The node at JSON Pointer *pointer* (already percent-decoded) in *root*, or None."""
    target = root
    for raw_token in pointer.split("/")[1:] if pointer else ():
        if _BAD_POINTER_ESCAPE.search(raw_token):
            return None
        token = raw_token.replace("~1", "/").replace("~0", "~")
        if isinstance(target, dict) and token in target:
            target = target[token]
        elif isinstance(target, list) and _POINTER_INDEX.fullmatch(token) and int(token) < len(target):
            # Path refs can pass through arrays, e.g. zod-to-json-schema's "#/properties/a/anyOf/0".
            target = target[int(token)]
        else:
            return None
    return target


def _local_ref_pointer(ref: Any) -> str | None:
    """The JSON Pointer a document-local ``$ref`` names; None for remote refs and plain-name anchors."""
    if not isinstance(ref, str) or not ref.startswith("#"):
        return None
    pointer = unquote(ref[1:])  # a $ref is a URI reference: percent-decode the fragment
    return pointer if not pointer or pointer.startswith("/") else None


def resolve_local_schema_ref(schema: Any, root_schema: Any, seen_refs: frozenset[str] = frozenset()) -> Any:
    """Follow a document-local ``$ref`` in *schema* against *root_schema*. Remote, malformed or
    dangling refs come back unchanged; sibling keywords are kept, and the referenced schema wins
    where they conflict."""
    if not isinstance(schema, dict) or not isinstance(root_schema, dict):
        return schema
    ref = schema.get("$ref")
    pointer = _local_ref_pointer(ref)
    if pointer is None or ref in seen_refs:
        return schema
    target = _resolve_pointer(root_schema, pointer)
    if not isinstance(target, dict):
        return schema
    resolved = resolve_local_schema_ref(target, root_schema, seen_refs | {ref})
    siblings = {key: value for key, value in schema.items() if key != "$ref"}
    if not siblings or not isinstance(resolved, dict):
        return resolved
    combined = dict(resolved)
    for key, value in siblings.items():
        combined.setdefault(key, value)
    return combined


# Keywords whose subschemas apply to the same value as the schema that holds them.
_IN_PLACE_LISTS = ("allOf", "anyOf", "oneOf")
_IN_PLACE_SCHEMAS = ("if", "then", "else")
_IN_PLACE_MAPS = ("dependentSchemas", "dependencies")


@dataclass(frozen=True, slots=True)
class Renames:
    """The property keys one sanitizer walk renamed, by JSON Pointer of the object schema whose
    ``properties`` held them (``{sanitized: original}``), with the renamed schema to walk the
    model's arguments against."""

    schema: Mapping[str, Any]
    by_pointer: Mapping[str, Mapping[str, str]]

    def __bool__(self) -> bool:
        return bool(self.by_pointer)

    def apply(self, args: Any) -> Any:
        """*args*, written against the sanitized schema, with every renamed key restored. Where
        several applicable schemas declare one key, the first in document order decides."""
        return self._restore(args, ("",)) if self.by_pointer and isinstance(args, dict) else args

    def _restore(self, value: Any, pointers: tuple[str, ...] | list[str]) -> Any:
        if isinstance(value, dict):
            nodes = self._applicable(pointers)
            out = {}
            for key, child in value.items():
                original, children = self._member(nodes, key)
                out[original] = self._restore(child, children) if children else child
            return out
        if isinstance(value, list):
            nodes = self._applicable(pointers)
            return [self._restore(item, children) if (children := self._element(nodes, i)) else item
                    for i, item in enumerate(value)]
        return value

    def _member(self, nodes: list[tuple[str, dict]], key: str) -> tuple[str, list[str]]:
        original: str | None = None
        children = []
        for pointer, node in nodes:
            props = node.get("properties")
            if isinstance(props, dict) and key in props:
                if original is None:
                    original = self.by_pointer.get(pointer, {}).get(key, key)
                children.append(f"{pointer}/properties/{_escape(key)}")
                continue
            matched = False
            patterns = node.get("patternProperties")
            for pattern in patterns if isinstance(patterns, dict) else ():
                try:
                    if re.search(pattern, key):
                        children.append(f"{pointer}/patternProperties/{_escape(pattern)}")
                        matched = True
                except re.error:
                    continue
            for keyword in ("additionalProperties", "unevaluatedProperties"):
                if not matched and isinstance(node.get(keyword), dict):
                    children.append(f"{pointer}/{keyword}")
        return (key if original is None else original), children

    @staticmethod
    def _element(nodes: list[tuple[str, dict]], index: int) -> list[str]:
        children = []
        for pointer, node in nodes:
            prefix, items = node.get("prefixItems"), node.get("items")
            if isinstance(prefix, list):  # 2020-12: prefixItems, then items
                if index < len(prefix):
                    children.append(f"{pointer}/prefixItems/{index}")
                elif isinstance(items, dict):
                    children.append(f"{pointer}/items")
            elif isinstance(items, list):  # draft 4-7 tuple form: items, then additionalItems
                if index < len(items):
                    children.append(f"{pointer}/items/{index}")
                elif isinstance(node.get("additionalItems"), dict):
                    children.append(f"{pointer}/additionalItems")
            elif isinstance(items, dict):
                children.append(f"{pointer}/items")
            for keyword in ("contains", "unevaluatedItems"):
                if isinstance(node.get(keyword), dict):
                    children.append(f"{pointer}/{keyword}")
        return children

    def _applicable(self, pointers: tuple[str, ...] | list[str]) -> list[tuple[str, dict]]:
        """Every schema node that applies to the value at *pointers*: the nodes themselves, then
        (depth first, document order) local ``$ref`` targets and in-place subschemas."""
        out: list[tuple[str, dict]] = []
        seen: set[str] = set()
        stack = list(reversed(pointers))
        while stack:
            pointer = stack.pop()
            node = _resolve_pointer(self.schema, pointer)
            if pointer in seen or not isinstance(node, dict):
                continue
            seen.add(pointer)
            out.append((pointer, node))
            stack.extend(reversed(list(_in_place_children(pointer, node))))
        return out


def _in_place_children(pointer: str, node: dict) -> Iterator[str]:
    ref_pointer = _local_ref_pointer(node.get("$ref"))
    if ref_pointer is not None:
        yield ref_pointer
    for keyword in _IN_PLACE_LISTS:
        branches = node.get(keyword)
        for i in range(len(branches)) if isinstance(branches, list) else ():
            yield f"{pointer}/{keyword}/{i}"
    for keyword in _IN_PLACE_SCHEMAS:
        if isinstance(node.get(keyword), dict):
            yield f"{pointer}/{keyword}"
    for keyword in _IN_PLACE_MAPS:
        subschemas = node.get(keyword)
        for name, sub in subschemas.items() if isinstance(subschemas, dict) else ():
            if isinstance(sub, dict):
                yield f"{pointer}/{keyword}/{_escape(name)}"


NO_RENAMES = Renames({}, {})


def sanitize_parameters(params: Any, name: str = "<tool>") -> tuple[dict, Renames]:
    """One tool's provider-facing parameters schema and the renames that produced it."""
    if not isinstance(params, dict):  # missing / non-dict → minimal valid shape
        return _empty_object(), NO_RENAMES
    by_pointer: dict[str, dict[str, str]] = {}
    walked = _sanitize_node(params, "", by_pointer, name)
    top = dict(walked) if isinstance(walked, dict) else {}  # guarantee an object with properties on top
    top["type"] = "object"
    if not isinstance(top.get("properties"), dict):
        top["properties"] = {}
    if not isinstance(top.get("required"), list):
        top["required"] = []
    # The recursive pass only handles array-form ``type: [X, "null"]``; collapse anyOf unions
    # here, keeping ``nullable: true`` so coercion still reads ``"null"`` as None.
    top = strip_nullable_unions(top, keep_nullable_hint=True)
    top = _strip_top_level_combinators(top, path=name)
    renames = Renames(walked, by_pointer) if by_pointer and isinstance(walked, dict) else NO_RENAMES
    return _strip_ref_siblings(top), renames


def unrename_tool_args(params_schema: Any, args: Any) -> Any:
    """Model-emitted *args* with sanitized keys mapped back to the names in *params_schema*
    (the registered, unsanitized parameters)."""
    return sanitize_parameters(params_schema)[1].apply(args)


def sanitize_tool_schemas(tools: list[dict]) -> list[dict]:
    """Deep-copied ``tools`` (OpenAI format) with sanitized parameter schemas; safe to mutate."""
    return [_sanitize_single_tool(tool) for tool in tools] if tools else tools


def _sanitize_single_tool(tool: dict) -> dict:
    out = copy.deepcopy(tool)
    fn = out.get("function") if isinstance(out, dict) else None
    if isinstance(fn, dict):
        fn["parameters"] = sanitize_parameters(fn.get("parameters"), fn.get("name", "<tool>"))[0]
    return out


_REF_FORBIDDEN_SIBLINGS = frozenset({"default"})  # strict validators reject these beside ``$ref``


def _strip_ref_siblings(node: Any) -> Any:
    """Recursively drop forbidden siblings of ``$ref`` (Fireworks rejects ``default`` there)."""
    def strip(out: dict) -> dict:
        for key in _REF_FORBIDDEN_SIBLINGS if "$ref" in out else ():
            out.pop(key, None)
        return out
    return _rewrite(node, strip)


_TOP_LEVEL_FORBIDDEN_KEYS = ("allOf", "anyOf", "oneOf", "enum", "not")


def _strip_top_level_combinators(params: dict, *, path: str = "<tool>") -> dict:
    """Drop combinators from the TOP level only (Codex rejects them there). They are usually
    conditional-required hints, so validity is unchanged (handlers re-validate); nested ones
    stay."""
    if not isinstance(params, dict):
        return params
    out = dict(params)
    for key in [k for k in _TOP_LEVEL_FORBIDDEN_KEYS if k in out]:
        logger.debug("schema_sanitizer[%s]: stripped top-level %r combinator "
                     "from tool parameters (strict-backend compat)", path, key)
        del out[key]
    return out


def _is_null_branch(item: Any) -> bool:
    return isinstance(item, dict) and item.get("type") == "null"


def _carry_union_meta(outer: dict, replacement: dict, *, skip_default_on_ref: bool) -> None:
    """Copy outer-union metadata onto *replacement* where absent (``default`` is illegal beside
    ``$ref`` on strict backends, hence ``skip_default_on_ref``)."""
    for meta_key in _UNION_META_KEYS:
        if meta_key in outer and meta_key not in replacement and not (
                skip_default_on_ref and meta_key == "default" and "$ref" in replacement):
            replacement[meta_key] = outer[meta_key]


def strip_nullable_unions(schema: Any, *, keep_nullable_hint: bool = True) -> Any:
    """Collapse ``anyOf``/``oneOf`` nullable unions (MCP/Pydantic optional fields) to the single
    non-null branch: Anthropic rejects the null branch and optionality already lives in the parent's
    ``required``. Only when a null branch was dropped AND exactly one non-null branch survives.
    ``keep_nullable_hint`` sets ``nullable: true`` for runtime ``"null"`` → ``None`` coercion."""
    def collapse(stripped: dict) -> Any:
        for key in _UNION_KEYS:
            variants = stripped.get(key)
            if not isinstance(variants, list):
                continue
            non_null = [item for item in variants if not _is_null_branch(item)]
            if len(non_null) == 1 and len(non_null) != len(variants):
                replacement = dict(non_null[0]) if isinstance(non_null[0], dict) else {}
                if keep_nullable_hint:
                    replacement.setdefault("nullable", True)
                _carry_union_meta(stripped, replacement, skip_default_on_ref=True)
                return _rewrite(replacement, collapse)  # the survivor may itself be a union
        return stripped
    return _rewrite(schema, collapse)


_CONST_PRIMITIVE_TYPES: dict[type, str] = {
    bool: "boolean", int: "integer", float: "number", str: "string"}


def _const_branch_type(branch: Any) -> str | None:
    """Primitive JSON-Schema type of a pure ``const`` branch (declared ``type``, if any, must match;
    only ``title``/``description`` may accompany it), else None."""
    if not isinstance(branch, dict) or "const" not in branch \
            or set(branch) - {"const", "type", "title", "description"}:
        return None
    # ``type(value)`` lookup (not isinstance): bool is a subclass of int.
    json_type = _CONST_PRIMITIVE_TYPES.get(type(branch["const"]))
    return json_type if branch.get("type") in (None, json_type) else None


def collapse_const_unions(schema: Any) -> Any:
    """Collapse ``anyOf``/``oneOf`` unions of same-typed consts (Rust/TS MCP servers emit
    ``{"anyOf": [{"const": "red"}, {"const": "green"}]}``) to ``enum``; ported from block/goose
    ``tool_schema_normalize.rs`` (Apache-2.0). Only when EVERY non-null branch is a pure ``const``
    of one primitive type (``bool`` never merges with ``integer``); one ``{"type": "null"}`` branch
    is tolerated as ``nullable: true``. Branch order kept; outer metadata carried; input never
    mutated."""
    def collapse(out: dict) -> Any:
        for key in _UNION_KEYS:
            variants = out.get(key)
            if not isinstance(variants, list) or not variants:
                continue
            null_branches = [i for i in variants if _is_null_branch(i) and "const" not in i]
            const_branches = [item for item in variants if item not in null_branches]
            if len(null_branches) > 1 or not const_branches:
                continue
            branch_types = {_const_branch_type(item) for item in const_branches}
            if len(branch_types) != 1 or None in branch_types:
                continue
            replacement: dict = {
                "type": branch_types.pop(), "enum": [item["const"] for item in const_branches]}
            if null_branches:
                replacement["nullable"] = True
            _carry_union_meta(out, replacement, skip_default_on_ref=False)
            return replacement
        return out
    return _rewrite(schema, collapse)


_BARE_TYPE_NAMES = frozenset({"object", "string", "number", "integer", "boolean", "array", "null"})
# Values that are NOT schemas (recursing would treat a required name like "path" as a bare schema).
_NON_SCHEMA_LIST_KEYS = frozenset({"required", "enum", "examples", "dependentRequired"})
_SCHEMA_MAP_KEYS = frozenset({"properties", "$defs", "definitions", "patternProperties", "dependentSchemas"})
_SCHEMA_CHILD_KEYS = frozenset({
    "items", "additionalItems", "additionalProperties", "unevaluatedItems", "unevaluatedProperties",
    "contains", "propertyNames", "not", "if", "then", "else", "anyOf", "oneOf", "allOf", "prefixItems",
})


def _normalize_type_array(value: list, out: dict) -> None:
    """Normalize a ``type: [...]`` array into *out* (llama.cpp and Gemini-via-OpenAI reject arrays):
    one non-null type → ``type: X`` (+ ``nullable`` if ``null`` present); several → ``anyOf`` of
    single-type schemas so every branch survives; none → ``null``/object fallback."""
    has_null = "null" in value
    non_null = [t for t in value if isinstance(t, str) and t != "null"]
    if not non_null:
        out["type"] = "null" if has_null else "object"
        return
    if len(non_null) == 1:
        out["type"] = non_null[0]
    else:
        out["anyOf"] = [{"type": t} for t in non_null]
    if has_null:
        out.setdefault("nullable", True)


def _sanitize_node(node: Any, pointer: str, by_pointer: dict[str, dict[str, str]], name: str) -> Any:
    """Recursively sanitize a JSON-Schema fragment: bare-string schemas → ``{"type": <value>}``
    (unknown strings → permissive object); object nodes gain ``properties: {}``; ``type`` arrays
    are normalized; property keys are renamed to the provider-safe pattern (recorded in
    *by_pointer* under the node's pointer) and ``required`` follows, with entries missing from
    ``properties`` pruned."""
    if isinstance(node, str):
        if node in _BARE_TYPE_NAMES:
            return _empty_object() if node == "object" else {"type": node}
        return _empty_object()
    if isinstance(node, list):
        return [_sanitize_node(item, f"{pointer}/{i}", by_pointer, name) for i, item in enumerate(node)]
    if not isinstance(node, dict):
        return node
    # Renames computed up front so ``required`` remaps even when it precedes ``properties``.
    props_in = node.get("properties")
    prop_renames = _rename_property_keys(props_in) if isinstance(props_in, dict) else {}
    if prop_renames:
        by_pointer[pointer] = {new: old for old, new in prop_renames.items()}
        logger.debug("schema_sanitizer[%s%s]: renamed property keys %s (provider key pattern)",
                     name, pointer, prop_renames)
    out: dict = {}
    for key, value in node.items():
        child = f"{pointer}/{_escape(key)}"
        if key == "type" and isinstance(value, list):
            _normalize_type_array(value, out)
        elif key in _SCHEMA_MAP_KEYS and isinstance(value, dict):
            renames = prop_renames if key == "properties" else {}
            out[key] = {renames.get(k, k): _sanitize_node(v, f"{child}/{_escape(renames.get(k, k))}", by_pointer, name)
                        for k, v in value.items()}
        elif key == "dependencies" and isinstance(value, dict):
            out[key] = {k: _sanitize_node(v, f"{child}/{_escape(k)}", by_pointer, name) if isinstance(v, dict)
                        else copy.deepcopy(v) for k, v in value.items()}
        elif key in {"items", "additionalProperties"}:
            # Bool ``additionalProperties`` is valid; bool ``items`` is non-standard but preserved.
            out[key] = value if isinstance(value, bool) else _sanitize_node(value, child, by_pointer, name)
        elif key in _NON_SCHEMA_LIST_KEYS:
            if key == "required" and isinstance(value, bool):
                continue  # Legacy property flags are lifted by the parent below.
            if key == "required" and prop_renames and isinstance(value, list):
                out[key] = [prop_renames.get(r, r) if isinstance(r, str) else r for r in value]
            else:
                out[key] = copy.deepcopy(value) if isinstance(value, (list, dict)) else value
        elif key in _SCHEMA_CHILD_KEYS:
            out[key] = _sanitize_node(value, child, by_pointer, name)
        else:
            # Defaults, consts and extension metadata are literal data, not schemas.
            out[key] = copy.deepcopy(value)
    if isinstance(props_in, dict):
        lifted = [prop_renames.get(k, k) for k, v in props_in.items()
                  if isinstance(v, dict) and v.get("required") is True]
        if lifted:
            required = out.get("required", [])
            required = required if isinstance(required, list) else []
            out["required"] = required + [key for key in lifted if key not in required]
    if out.get("type") == "object":
        if not isinstance(out.get("properties"), dict):
            out["properties"] = {}
        # Always a list: a missing or non-list ``required`` reads as ``null`` on strict
        # OpenAI-compatible proxies.
        required = out.get("required")
        out["required"] = ([r for r in required if isinstance(r, str) and r in out["properties"]]
                           if isinstance(required, list) else [])
    return out


# ---- Reactive strips — only invoked after a backend rejects a schema ----
_STRIP_ON_RECOVERY_KEYS = frozenset({"pattern", "format"})
_SCHEMA_MARKERS = frozenset({"type", "anyOf", "oneOf", "allOf"})  # a node with one IS a schema


def _dict_nodes(node: Any):
    """Pre-order walk over every dict node (yielded before its values, so it may be mutated)."""
    if isinstance(node, dict):
        yield node
    children = node.values() if isinstance(node, dict) else node if isinstance(node, list) else ()
    for child in children:
        yield from _dict_nodes(child)


def _reactive_strip(
    tools: list[dict], strip_node: Callable[[dict], int], log_msg: str) -> tuple[list[dict], int]:
    """Apply *strip_node* (-> keywords removed) to every dict node of each tool's parameters, in
    place; OpenAI (``{"function": {"parameters"}}``) and Responses (``{"parameters"}``) formats."""
    stripped = 0
    for tool in tools or ():
        if not isinstance(tool, dict):
            continue
        fn = tool.get("function")
        params = fn.get("parameters") if isinstance(fn, dict) else None
        params = params if isinstance(params, dict) else tool.get("parameters")
        if isinstance(params, dict):
            stripped += sum(strip_node(node) for node in _dict_nodes(params))
    if stripped:
        logger.info(log_msg, stripped)
    return tools, stripped


def strip_pattern_and_format(tools: list[dict]) -> tuple[list[dict], int]:
    """Strip ``pattern``/``format`` in place — reactive, only after llama.cpp's grammar converter
    rejected a schema (its regex engine is a small ECMAScript subset); cloud providers use these as
    prompting hints. Only beside ``type``/combinators, so a property *named* ``pattern`` stays."""
    def _strip(node: dict) -> int:
        is_schema = bool(node.keys() & _SCHEMA_MARKERS)
        hits = [k for k in node if k in _STRIP_ON_RECOVERY_KEYS] if is_schema else []
        for k in hits:
            del node[k]
        return len(hits)
    return _reactive_strip(
        tools, _strip,
        "schema_sanitizer: stripped %d pattern/format keyword(s) from "
        "tool schemas (llama.cpp grammar-parse recovery)")


def strip_slash_enum(tools: list[dict]) -> tuple[list[dict], int]:
    """Strip ``enum`` keywords whose string values contain ``/``, in place: xAI's grammar compiler
    rejects them (HTTP 400 before any token) — typically MCP enums of HuggingFace model IDs."""
    def _strip(node: dict) -> int:
        enum_val = node.get("enum")
        if isinstance(enum_val, list) and any(isinstance(v, str) and "/" in v for v in enum_val):
            del node["enum"]
            return 1
        return 0
    return _reactive_strip(
        tools, _strip,
        "schema_sanitizer: stripped %d enum keyword(s) containing '/' "
        "from tool schemas (xAI Responses grammar-compile recovery)")
