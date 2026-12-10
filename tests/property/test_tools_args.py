"""TS06: argument coercion is the identity on schema-valid values, is invariant under
equivalent schema spellings, and never rounds a number.

TS07: every key the provider-facing schema renamed reaches the handler under its original
name, and names the server matches on (enum values) stay exact."""

import json
import re
from decimal import Decimal

from hypothesis import example, given, settings
from hypothesis import strategies as st
from jsonschema import Draft202012Validator

from tools.arg_coercion import coerce_value
from tools.schema_sanitizer import sanitize_tool_schemas, unrename_tool_args

_TYPES = ["string", "integer", "number", "boolean", "null", "array", "object"]
_KEYS = ["a", "b"]

_leaf = st.one_of(
    st.sampled_from(_TYPES).map(lambda t: {"type": t}),
    st.lists(st.sampled_from(_TYPES), min_size=1, max_size=4, unique=True).map(lambda ts: {"type": ts}),
    st.sampled_from(_TYPES[:-2]).map(lambda t: {"type": t, "nullable": True}),
    st.lists(st.sampled_from([1, 2.5, "x", "1", True, None]), min_size=1, max_size=3).map(lambda e: {"enum": e}),
)


def _extend(child):
    return st.one_of(
        st.lists(child, min_size=1, max_size=3).map(lambda bs: {"anyOf": bs}),
        st.lists(child, min_size=1, max_size=3).map(lambda bs: {"oneOf": bs}),
        child.map(lambda c: {"type": "array", "items": c}),
        st.dictionaries(st.sampled_from(_KEYS), child, max_size=2).map(lambda p: {"type": "object", "properties": p}),
        child.map(lambda c: {"$ref": "#/$defs/D", "_def": c}),
    )


_schema = st.recursive(_leaf, _extend, max_leaves=6)

_numeric_strings = st.sampled_from(["007", "1e-500", "12345678901234567890.5", "9007199254740993e0", "2.0",
                                    "0.1", "-3", " 7 ", "1_000", "nan", "inf", "1e400", "0.30000000000000004"])
_tricky_strings = st.sampled_from(["true", "False", "null", "[1, 2]", "{}", '{"a": "5"}', "[", "x", ""])
_scalar = st.one_of(st.none(), st.booleans(), st.integers(), st.floats(allow_nan=False, allow_infinity=False),
                    st.text(max_size=5), _numeric_strings, _tricky_strings)
_value = st.recursive(_scalar, lambda c: st.one_of(st.lists(c, max_size=3), st.dictionaries(st.sampled_from(_KEYS), c,
                                                                                            max_size=2)),
                      max_leaves=6)


def _lift_defs(schema):
    """Move each generated ``_def`` into a root ``$defs`` entry (last one wins per name)."""
    defs = {}

    def walk(node):
        if isinstance(node, list):
            return [walk(n) for n in node]
        if not isinstance(node, dict):
            return node
        node = {k: walk(v) for k, v in node.items()}
        if "_def" in node:
            name = f"D{len(defs)}"
            defs[name] = node.pop("_def")
            node["$ref"] = f"#/$defs/{name}"
        return node

    out = walk(schema)
    return {**out, "$defs": defs} if defs else out


def _twin(schema, root):
    """The desugared spelling: type lists and ``nullable`` as ``anyOf``, local ``$ref`` inlined."""
    if isinstance(schema, list):
        return [_twin(s, root) for s in schema]
    if not isinstance(schema, dict):
        return schema
    if "$ref" in schema:
        return _twin(root["$defs"][schema["$ref"].rsplit("/", 1)[1]], root)
    node = {k: _twin(v, root) for k, v in schema.items() if k != "$defs"}
    declared, nullable = node.pop("type", None), node.pop("nullable", False)
    if isinstance(declared, list):
        return {**node, "anyOf": [{"type": t} for t in declared]} if not node.get("anyOf") else \
            {"allOf": [node, {"anyOf": [{"type": t} for t in declared]}]}
    if declared is not None:
        node = {**node, "type": declared}
    return {"anyOf": [node, {"type": "null"}]} if nullable else node


def _valid(value, faithful):
    return Draft202012Validator(faithful).is_valid(value)


def _same(a, b):
    return json.dumps(a, sort_keys=True) == json.dumps(b, sort_keys=True) and type(a) is type(b)


@settings(max_examples=3000, deadline=None)
@given(_schema.map(_lift_defs), _value)
@example({"type": ["string", "integer"]}, "007")
@example({"anyOf": [{"type": "string"}, {"type": "integer"}]}, "007")
@example({"type": ["string", "boolean"]}, "true")
@example({"type": "number"}, "1e-500")
@example({"type": "number"}, "12345678901234567890.5")
@example({"type": "string", "nullable": True}, "null")
def test_coercion_is_identity_on_valid_values_and_spelling_invariant(schema, value):
    faithful = _twin(schema, schema)
    out = coerce_value(value, schema)
    if _valid(value, faithful):
        assert _same(out, value)
    assert _same(out, coerce_value(value, faithful))
    assert _same(coerce_value(out, schema), out)
    if isinstance(value, str) and isinstance(out, (int, float)) and not isinstance(out, bool):
        assert Decimal(str(out)) == Decimal(value.strip())


@settings(max_examples=500, deadline=None)
@given(st.sampled_from(["integer", "number"]), st.integers(-(10**30), 10**30), st.integers(-400, 400))
def test_numeric_strings_coerce_only_to_the_number_they_denote(kind, mantissa, exponent):
    text = f"{mantissa}e{exponent}"
    out = coerce_value(text, {"type": kind})
    assert out == text or Decimal(str(out)) == Decimal(text)


_PROP_KEY = re.compile(r"[a-zA-Z0-9_.-]{1,64}")
_RAW_KEYS = ["a", "a b", "a_b", "a/b", "@type", "$filter", "x/y", "t~0", "k" * 65, "k" * 64, "é"]


def _object(props, extra):
    node = {"type": "object", "properties": props}
    if extra == "additional":
        node["additionalProperties"] = {"type": "object", "properties": {"a b": {"type": "string"}}}
    elif extra == "pattern":
        node["patternProperties"] = {"^p": {"type": "object", "properties": {"x/y": {"type": "string"}}}}
    return node


_san_leaf = st.one_of(st.sampled_from(["string", "integer", "boolean"]).map(lambda t: {"type": t}),
                      st.just({"type": "string", "enum": ["a b", "x/y", "@type"]}))


def _san_extend(child):
    return st.one_of(
        st.builds(_object, st.dictionaries(st.sampled_from(_RAW_KEYS), child, min_size=1, max_size=4),
                  st.sampled_from([None, "additional", "pattern"])),
        st.lists(child, min_size=1, max_size=3).flatmap(
            lambda bs: st.sampled_from(["anyOf", "oneOf", "allOf"]).map(lambda k: {k: bs})),
        child.map(lambda c: {"type": "array", "items": c}),
        child.map(lambda c: {"$ref": "#/$defs/D", "_def": c}),
    )


def _namespace(schema):
    """Prefix every ``properties`` dict's keys with a per-node tag, so two schemas that apply to one
    value never declare names that sanitize alike (a genuinely ambiguous key); collisions among
    siblings stay."""
    counter = iter(range(10**6))

    def walk(node):
        if isinstance(node, list):
            return [walk(n) for n in node]
        if not isinstance(node, dict):
            return node
        node = {k: walk(v) for k, v in node.items()}
        if isinstance(node.get("properties"), dict):
            tag = f"n{next(counter)}."
            node["properties"] = {tag + k: v for k, v in node["properties"].items()}
            node["required"] = list(node["properties"])[:1]
        return node

    return walk(schema)


_params = st.recursive(_san_leaf, _san_extend, max_leaves=8).map(
    lambda s: _lift_defs({"type": "object", "properties": {"root": _namespace(s)}}))


class _Choices:
    def __init__(self, stream):
        self._stream = iter(stream)

    def pick(self, n):
        return next(self._stream, 0) % n


def _resolve(node, root):
    return root["$defs"][node["$ref"].rsplit("/", 1)[1]] if "$ref" in node else node


def _instance(orig, san, oroot, sroot, choices):
    """(model args, handler args) for one value of *orig*, read off the sanitized twin *san*."""
    orig, san = _resolve(orig, oroot), _resolve(san, sroot)
    for keyword in ("anyOf", "oneOf", "allOf"):
        if keyword in orig:
            i = choices.pick(len(orig[keyword]))
            return _instance(orig[keyword][i], san[keyword][i], oroot, sroot, choices)
    if orig.get("type") == "array":
        pairs = [_instance(orig["items"], san["items"], oroot, sroot, choices) for _ in range(1 + choices.pick(2))]
        return [m for m, _ in pairs], [e for _, e in pairs]
    if orig.get("type") != "object":
        return "v", "v"
    model, handler = {}, {}
    props, san_props = orig.get("properties", {}), san["properties"]
    assert len(san_props) == len(props), "sanitized sibling keys must stay unique"
    for okey, skey in zip(props, san_props):
        assert _PROP_KEY.fullmatch(skey)
        if choices.pick(2) == 0:
            model[skey], handler[okey] = _instance(props[okey], san_props[skey], oroot, sroot, choices)
    for extra_key, keyword in (("zz", "additionalProperties"), ("p1", "patternProperties")):
        sub = orig.get(keyword)
        if isinstance(sub, dict) and choices.pick(2) == 0:
            sub_o, sub_s = (sub, san[keyword]) if keyword == "additionalProperties" else (sub["^p"],
                                                                                          san[keyword]["^p"])
            model[extra_key], handler[extra_key] = _instance(sub_o, sub_s, oroot, sroot, choices)
    return model, handler


def _sanitized(params):
    return sanitize_tool_schemas([{"type": "function", "function": {"name": "t", "parameters": params}}])[0][
        "function"]["parameters"]


_SAN_BAD_KEY_IN_UNION = {"type": "object", "properties": {"cfg": {"anyOf": [
    {"type": "object", "properties": {"bad key": {"type": "string"}}},
    {"type": "array", "items": {"type": "string"}}]}}}
_SAN_KEY_IN_ADDITIONAL = {"type": "object", "properties": {"m": {"type": "object", "additionalProperties": {
    "type": "object", "properties": {"x y": {"type": "string"}}}}}}
_SAN_KEY_IN_ALL_OF = {"type": "object", "properties": {"o": {"allOf": [
    {"type": "object", "properties": {"a/b": {"type": "string"}}}]}}}


@settings(max_examples=2000, deadline=None)
@given(_params, st.lists(st.integers(0, 7), min_size=64, max_size=64))
@example(_SAN_BAD_KEY_IN_UNION, [0] * 64)
@example(_SAN_KEY_IN_ADDITIONAL, [0] * 64)
@example(_SAN_KEY_IN_ALL_OF, [0] * 64)
def test_unrename_restores_every_key_the_sanitizer_renamed(params, stream):
    san = _sanitized(params)
    model, handler = _instance(params, san, params, san, _Choices(stream))
    assert unrename_tool_args(params, model) == handler
    assert json.dumps(_enums(params)) == json.dumps(_enums(san))


def _enums(node):
    if isinstance(node, list):
        return [e for n in node for e in _enums(n)]
    if not isinstance(node, dict):
        return []
    return ([node["enum"]] if "enum" in node else []) + [e for k, v in node.items() if k != "enum" for e in _enums(v)]
