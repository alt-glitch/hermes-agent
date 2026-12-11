"""TS07: every key the model-facing schema renamed reaches the server in its own spelling.

Schemas are generated recursively from properties, items, anyOf / oneOf / allOf, additionalProperties
and `$defs` / `$ref`, with keys drawn from a set that includes provider-illegal ones (`@type`,
`$filter`, `a b`, `x/y`, 65+ characters, keys that sanitize alike). An argument object is generated
from the server's schema; the model's copy of it is derived by walking the server's schema and the
converted one side by side (the converted schema keeps every `properties` map in order). Asserted:
`Keys.restore(model's arguments) == server's arguments`; every key the model sees matches the
provider pattern; sibling keys stay distinct.

Baseline counterexample (`main`, `san.py`): `cfg: anyOf[{object, properties: {"bad key"}}, array]`.
The model sees `bad_key` and main's handler receives `{"cfg": {"bad_key": "v"}}`; it is the first
`@example`. `tests/differential/test_tools_mcp_vs_main.py` shows the same on `main` end to end.
"""
from __future__ import annotations

import re
from typing import Any

from hypothesis import example, given, settings
from hypothesis import strategies as st

from hermes.tools.mcp._schema import parameters

PROVIDER_KEY = re.compile(r"^[a-zA-Z0-9_.-]{1,64}$")
KEYS = st.sampled_from(["a", "b", "name", "@type", "$filter", "a b", "a_b", "x/y", "x_y", "k" * 70, "k" * 64,
                        "bad key", "bad_key", "é", "a.b"])
LEAF = st.sampled_from([{"type": "string"}, {"type": "integer"}, {"type": "boolean"}])


def _schemas(depth: int) -> st.SearchStrategy[dict[str, Any]]:
    if depth <= 0:
        return LEAF
    inner = _schemas(depth - 1)
    obj = st.dictionaries(KEYS, inner, min_size=1, max_size=4).map(lambda p: {"type": "object", "properties": p})
    arr = inner.map(lambda s: {"type": "array", "items": s})
    union = st.tuples(st.sampled_from(["anyOf", "oneOf"]), st.lists(st.one_of(obj, arr), min_size=2, max_size=3)).map(
        lambda t: {t[0]: t[1]})
    every = st.lists(obj, min_size=2, max_size=2).map(lambda bs: {"allOf": bs})
    rest = inner.map(lambda s: {"type": "object", "properties": {}, "additionalProperties": s})
    return st.one_of(LEAF, obj, arr, union, every, rest)


roots = st.tuples(st.dictionaries(KEYS, _schemas(3), min_size=1, max_size=5),
                  st.dictionaries(st.sampled_from(["Thing", "Other"]), _schemas(2), max_size=2), st.booleans())


def _root(props: dict[str, Any], defs: dict[str, Any], use_refs: bool) -> dict[str, Any]:
    root: dict[str, Any] = {"type": "object", "properties": dict(props)}
    if defs:
        root["$defs"] = defs
        if use_refs:
            for name in defs:
                root["properties"][f"ref {name}"] = {"$ref": f"#/$defs/{name}"}
    return root


def _resolve(node: Any, root: dict[str, Any]) -> Any:
    if isinstance(node, dict) and isinstance(node.get("$ref"), str) and node["$ref"].startswith("#/$defs/"):
        return root.get("$defs", {}).get(node["$ref"].split("/")[-1], {})
    return node


def _instance(draw: Any, server: Any, model: Any, sroot: dict[str, Any], mroot: dict[str, Any]) -> tuple[Any, Any]:
    """One value valid for *server*, and the same value as the model spells it under *model*."""
    server, model = _resolve(server, sroot), _resolve(model, mroot)
    if not isinstance(server, dict):
        return "v", "v"
    for key in ("anyOf", "oneOf"):
        if isinstance(server.get(key), list):
            i = draw(st.integers(0, len(server[key]) - 1))
            return _instance(draw, server[key][i], model[key][i], sroot, mroot)
    if isinstance(server.get("allOf"), list):
        out_s: dict[str, Any] = {}
        out_m: dict[str, Any] = {}
        for sb, mb in zip(server["allOf"], model["allOf"], strict=True):
            s, m = _instance(draw, sb, mb, sroot, mroot)
            out_s.update(s)
            out_m.update(m)
        return out_s, out_m
    kind = server.get("type")
    if kind == "array":
        s, m = _instance(draw, server["items"], model["items"], sroot, mroot)
        return [s], [m]
    if kind == "object":
        out_s, out_m = {}, {}
        pairs = list(zip(server.get("properties", {}).items(), model.get("properties", {}).items(), strict=True))
        for (skey, ssub), (mkey, msub) in pairs:
            if draw(st.booleans()):
                out_s[skey], out_m[mkey] = _instance(draw, ssub, msub, sroot, mroot)
        if isinstance(server.get("additionalProperties"), dict) and draw(st.booleans()):
            out_s["extra key"], out_m["extra key"] = _instance(draw, server["additionalProperties"],
                                                                model["additionalProperties"], sroot, mroot)
        return out_s, out_m
    return {"integer": (1, 1), "boolean": (True, True)}.get(kind, ("v", "v"))


def _model_keys(node: Any) -> list[list[str]]:
    """Every `properties` key list in the model-facing schema."""
    if isinstance(node, list):
        return [keys for item in node for keys in _model_keys(item)]
    if not isinstance(node, dict):
        return []
    found = [list(node["properties"])] if isinstance(node.get("properties"), dict) else []
    return found + [keys for value in node.values() for keys in _model_keys(value)]


@settings(max_examples=400, deadline=None)
@given(roots, st.data())
@example(({"cfg": {"anyOf": [{"type": "object", "properties": {"bad key": {"type": "string"}}},
                             {"type": "array", "items": {"type": "string"}}]}}, {}, False), None)
def test_restored_arguments_use_the_servers_keys(root_parts: tuple[Any, Any, bool], data: Any) -> None:
    server = _root(*root_parts)
    model, keys = parameters(server)
    for siblings in _model_keys(model):
        assert all(PROVIDER_KEY.fullmatch(k) for k in siblings), siblings
        assert len(set(siblings)) == len(siblings)
    if data is None:
        sent_server = {"cfg": {"bad key": "v"}}
        sent_model = {"cfg": {"bad_key": "v"}}
    else:
        sent_server, sent_model = _instance(data.draw, server, model, server, model)
    restored = keys.restore(sent_model) if keys is not None else sent_model
    assert restored == sent_server
