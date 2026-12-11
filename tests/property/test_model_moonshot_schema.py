"""Kimi's tools[]: any JSON schema a tool declares (MCP servers send all kinds) goes out in the subset
Moonshot accepts, or the request 400s ("not a valid moonshot flavored json schema") on every turn.
Every property schema has a type, an `anyOf` parent has none, a scalar enum holds no null or "", every
object names a `required` list of its own properties, and no `nullable` remains.
"""
from __future__ import annotations

from typing import Any

from hypothesis import given
from hypothesis import strategies as st

from hermes.model import moonshot_schema

LEAF = st.fixed_dictionaries({}, optional={
    "type": st.sampled_from(["string", "integer", "number", "boolean", "null", "", ["string", "null"]]),
    "enum": st.lists(st.sampled_from(["a", "", None, 1, True]), max_size=3),
    "nullable": st.booleans(), "description": st.just("d")})
SCHEMA = st.recursive(LEAF, lambda inner: st.one_of(
    st.fixed_dictionaries({"properties": st.dictionaries(st.sampled_from(["a", "b", "c"]), inner, max_size=3)},
                          optional={"type": st.just("object"), "required": st.lists(st.sampled_from(["a", "z"]))}),
    st.fixed_dictionaries({"anyOf": st.lists(st.one_of(inner, st.just({"type": "null"})), min_size=1, max_size=3)},
                          optional={"type": st.just("string")}),
    st.fixed_dictionaries({"items": inner}, optional={"type": st.just("array")})), max_leaves=8)


def _check(node: Any) -> None:
    if not isinstance(node, dict):
        return
    assert "nullable" not in node
    if "anyOf" in node:
        assert "type" not in node
        for branch in node["anyOf"]:
            _check(branch)
        return
    assert node.get("type") not in (None, "") or "$ref" in node
    if node.get("type") in ("string", "integer", "number", "boolean") and "enum" in node:
        assert node["enum"] and None not in node["enum"] and "" not in node["enum"]
    if node.get("type") == "object":
        assert isinstance(node.get("required"), list)
        assert set(node["required"]) <= set(node.get("properties") or {})
    for child in (node.get("properties") or {}).values():
        _check(child)
    if isinstance(node.get("items"), dict):
        _check(node["items"])


@given(SCHEMA)
def test_any_schema_goes_out_in_moonshots_subset(schema: dict[str, Any]) -> None:
    parameters = {"type": "object", "properties": {"x": schema}}
    tool = {"type": "function", "function": {"name": "t", "parameters": parameters}}
    (out,) = moonshot_schema.tools([tool])
    _check(out["function"]["parameters"])
    assert tool["function"]["parameters"]["properties"]["x"] is schema  # the caller's copy is untouched
