"""TS06: argument coercion is the identity on schema-valid values, is invariant under
equivalent schema spellings, and never rounds a number."""

import json
from decimal import Decimal

from hypothesis import example, given, settings
from hypothesis import strategies as st
from jsonschema import Draft202012Validator

from tools.arg_coercion import coerce_value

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

